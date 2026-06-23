C gap_dollar_cont.f
C Source: NASTRAN/mis/ascm05.f line 14-15
C Pattern: $ at end of fixed-format line + subsequent continuation.
C          When $ terminates a statement, preprocessor may fail to strip
C          col-6 continuation markers from the following lines,
C          leaving orphan digits in the joined text.
C ifort:     OK
C deepf2c:   FAIL (Expected DELIMITER at col 183: '2')
      PROGRAM DOLLAR_CONT
C Two continuations after a line ending with $
      INTEGER A(5,5),B(5,5),C(5,5),D(5,5),E(5,5),F(5,5),G(5,5),H(5,5),I(5$
     1,5),J(5,5),K(5,5),L(5,5),M(5,5),N(5,5),O(5,5),P(5,5),Q(5,5),R(5,5)$
      PRINT *, 'OK'
      END
