C gap_cont_marker_bleed.f
C Source: NASTRAN/mis/ascm05.f (line 5, col 183)
C Pattern: Fixed-format continuation markers (col 6: '1','2','3','4','5')
C          are not stripped by preprocessor when joining lines.
C          Result: orphan digits embedded in EQUIVALENCE/declarations.
C ifort:     OK
C alforce:   FAIL (parse: Expected DELIMITER at col 183: '2')
      PROGRAM CONT_MARKER_BLEED
      INTEGER A(5,5),B(5,5),C(5,5),D(5,5),E(5,5)
     1,F(5,5),G(5,5),H(5,5),I(5,5),J(5,5)
     2,K(5,5),L(5,5),M(5,5),N(5,5),O(5,5)
      EQUIVALENCE (A,B),(C,D),(E,F)
     1,(G(1,1),H(1,1)),(I(1,1),J(1,1))
     2,(K(1,1),L(1,1)),(M(1,1),N(1,1))
      A(1,1) = 1
      PRINT *, 'EQUIV OK'
      END
