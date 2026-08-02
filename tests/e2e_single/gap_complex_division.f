C gap_complex_division.f -- Source: benchmarks/NASTRAN-95/source/mis/allmat.f
C ifort:       OK (compile & run)
C deepf2c:     FAIL (build: extracting .r from complex division result
C                triggers implicit float conversion, error:
C                'request for member r in non-class type f2c_r4')
C
C Issue: COMPLEX division result accessed via .r (real part) causes
C        type mismatch because the division operator returns f2c_r4.
      PROGRAM GAP_COMPLEX_DIVISION
      COMPLEX A(2), B(2), C
      A(1) = (1.0, 2.0)
      B(1) = (3.0, 4.0)
      C = -(A(1) / B(1))
      PRINT *, REAL(C), AIMAG(C)
      END
