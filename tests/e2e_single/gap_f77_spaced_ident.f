C gap_f77_spaced_ident.f
C Source: NASTRAN/mis/ascm05.f (line 15)
C Pattern: F77-style spaced identifiers in fixed-format continuation.
C          "PTBS2" written as "PTBS 2" — Fortran ignores spaces in names.
C          Preprocessor preserves the space; parser sees "2" as integer
C          followed by "(1,1)" which is a syntax error.
C ifort:     OK / gfortran: OK
C deepf2c:   FAIL (parse: Expected DELIMITER at col ~183: '1'/'2')
      PROGRAM F77_SPACED_IDENT
      INTEGER CNT(5),CNT 1(5),CNT 2(5),CNT 3(5)
      EQUIVALENCE (CNT(1),CNT 1(1))
     1,(CNT 2(1),CNT 3(1))
      CNT 1(1) = 1
      PRINT *, 'EQUIV OK'
      END
