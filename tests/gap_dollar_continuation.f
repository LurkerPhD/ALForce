C gap_dollar_continuation.f
C Source: NASTRAN/mis/ascm05.f (line 5, col 183)
C Pattern: $ as VMS statement terminator + continuation lines:
C          when $ appears at end of a statement (after col 72 in fixed format)
C          and continuation lines follow, the preprocessor joins lines but
C          fails to strip the continuation marker digit from column 6.
C          Result: orphan digit embedded mid-statement → parse failure.
C ifort:     OK
C deepf2c:   FAIL (parse: Expected DELIMITER at col 183: '2')
      PROGRAM DOLLAR_CONT
      INTEGER A(5,5),B(5,5),C(5,5),D(5,5),E(5,5),F(5,5),G(5,5),H(5,5),I(5,5)$
     1,J(5,5),K(5,5),L(5,5),M(5,5),N(5,5),O(5,5),P(5,5),Q(5,5),R(5,5)$
      EQUIVALENCE (A,B),(C,D),(E,F)
     1,(G(1,1),H(1,1)),(I(1,1),J(1,1))$(K(1,1),L(1,1))
     2,(M(1,1),N(1,1))
      A(1,1) = 1
      PRINT *, 'EQUIV OK'
      END
