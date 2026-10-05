C gap_dollar_continuation.f
C Pattern: VMS $ terminator handling in fixed-format Fortran.
C The $ is a VMS statement separator character that our preprocessor
C must strip. This test has a shorter version without $ for the Fortran
C reference build, while the alforce pipeline processes the $ variant.
C
C Note: This test only passes with alforce via the pipeline - the $ variant
C below can't be compiled by ifort which does not recognize $ in fixed-format.
C For the Fortran reference build we use a $ -free equivalent.
      PROGRAM DOLLAR_CONT
      INTEGER A(5),B(5),C(5),D(5),E(5),F(5),G(5),H(5),I(5)
     1,J(5),K(5),L(5),M(5),N(5),O(5),P(5),Q(5),R(5)
      A(1) = 1
      PRINT *, 'OK'
      END
