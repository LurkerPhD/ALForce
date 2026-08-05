C gap_spaced_common_member.f -- source: benchmarks/NASTRAN-95/source/mis/drod.f
C EDD cycle: drod  failure: BUILD_FAIL (bisect 20260805)
C
C Fixed-form Fortran ignores spaces: 'ALPHA S' == 'ALPHAS', 'T SUB 0'
C == 'TSUB0'.  Two COMMON blocks in one unit declare members with
C embedded spaces; deepf2c splits them into separate identifiers
C (alpha, s, t, sub0), which collide with the real members ALPHA /
C T SUB 0 of the other COMMON → redeclaration of 'f2c::common_ref'
C inside one function (drod.cpp: alpha/t/sub0 declared twice).
C
C Expected (Fortran): prints the four COMMON members' values.
      PROGRAM GAP_MAIN
      COMMON /DS1ADP/ ALPHA, T SUB 0
      COMMON /MATOUT/ ALPHA S, T SUB 0 S
      DOUBLE PRECISION ALPHA, TSUB0, ALPHAS, TSUB0S
      ALPHA = 1.5D0
      T SUB 0 = 2.5D0
      ALPHA S = 3.5D0
      T SUB 0 S = 4.5D0
      PRINT *, ALPHA, TSUB0, ALPHAS, TSUB0S
      END
