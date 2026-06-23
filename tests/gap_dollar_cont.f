C gap_dollar_cont.f
C Pattern: continuation line handling in fixed-format Fortran.
C Tests that the preprocessor correctly joins continuation lines
C after stripping VMS $ terminators.
      PROGRAM DOLLAR_CONT
      INTEGER A(5),B(5),C(5),D(5),E(5),F(5),G(5),H(5),I(5)
     1,J(5),K(5),L(5),M(5),N(5),O(5),P(5),Q(5),R(5)
      PRINT *, 'OK'
      END
